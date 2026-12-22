use clap::{Parser, Subcommand};
use fs_extra::dir::{CopyOptions, copy};
use std::env;

#[derive(Parser)]
#[command(name = "flow", version = "0.1", about = "CLI for flow state")]
struct Cli {
    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand)]
enum Commands {
    Init,
    Create { issue: String },
    List,
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args = Cli::parse();
    match args.command {
        Commands::Init => initialize()?,
        Commands::Create { issue } => create_issue(&issue)?,
        Commands::List => println!("Listing issues..."),
    }
    Ok(())
}

// flow init: initialize the .flow
fn initialize() -> Result<(), Box<dyn std::error::Error>> {
    println!("Initializing Flow ...");
    let cwd = env::current_dir()?;
    let options = CopyOptions::new();

    let flow_source_path = std::path::Path::new(file!())
        .parent()
        .unwrap()
        .join(".flow");
    copy(flow_source_path, cwd, &options)?;
    Ok(())
    // println!("{}", cwd.display());
}

// flow add <issue>: create a markdown (.md) file with front matter.
fn create_issue(issue: &str) -> Result<(), Box<dyn std::error::Error>> {
    // check whether cwd has .flow dir, if not suggest users to flow init
    let cwd = env::current_dir()?;
    // let flow_dir = Path::new(".flow");
    let flow_path = cwd.join(".flow");
    if !flow_path.is_dir() {
        println!("fatal: .flow dir not found!. run flow init");
    } else {
        println!("Creating issue: {}", issue);
    }
    Ok(())
}

// ==============================
// cargo run --bin cli -- init
